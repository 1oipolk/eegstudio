"""Steps ① and ② of the sEEG branch over the whole patient timeline. Synthetic records built to hold each case: a contact that fits no neighbour all along (step ①'s,
not a bad stretch of step ②), an intermittent saturation, short bursts, a seizure-like stretch (a whole shaft 8x louder, still correlated: NOT bad), a stimulation
(NOT a fault)."""
import numpy as np
import pytest

from eegstudio.seeg import assess as asx
from eegstudio.seeg import config as sc
from eegstudio.seeg.quality import Quality, compute_quality
from eegstudio.seeg.record import SeegRecord
from seegfile import contact_names, write_seeg_record

NAMES = contact_names()  # A'1..A'6, B'1..B'5, H'1..H'4
FS = 1000.0
SEC = 300


def signal(seed, *, bad_all=None, rail=None, bursts=None, seizure=None, stim_rail=None):
    rng = np.random.default_rng(seed)
    n = int(FS * SEC)
    t = np.arange(n) / FS
    common = {s: 50 * np.sin(2 * np.pi * f * t + p) + 25 * rng.standard_normal(n) for s, f, p in (("A", 7, 0.0), ("B", 9, 1.0), ("H", 11, 2.0))}
    x = np.array([common[c[0]] + 12 * rng.standard_normal(n) + 100 for c in NAMES])
    if bad_all:  # a contact that fits neither neighbour, all along
        x[NAMES.index(bad_all)] = 150 * rng.standard_normal(n)
    if rail:  # (contact, start s, seconds): at the ADC rail
        c, a, d = rail
        x[NAMES.index(c), int(a * FS):int((a + d) * FS)] = 32700 * 0.390625
    if bursts:  # (contact, [start s]): 0.4 s of a big, non-shared transient
        c, starts = bursts
        for a in starts:
            i = int(a * FS)
            x[NAMES.index(c), i:i + 400] += 2500 * rng.standard_normal(400)
    if seizure:  # (shaft, start s, seconds): the whole shaft 8x louder, still correlated
        sh, a, d = seizure
        sl = slice(int(a * FS), int((a + d) * FS))
        for i, c in enumerate(NAMES):
            if c[0] == sh:
                x[i, sl] = 100 + 8 * (x[i, sl] - 100)
    if stim_rail:  # (contacts, start s, seconds): saturated during a stimulation
        cs, a, d = stim_rail
        for c in cs:
            x[NAMES.index(c), int(a * FS):int((a + d) * FS)] = 32700 * 0.390625
    return x


@pytest.fixture(scope="module")
def timeline(tmp_path_factory):
    root = tmp_path_factory.mktemp("assess")
    stim = [dict(start=200.0, end=205.0, contacts=["A'5", "A'6"], ma=1.0, text="Stim Start A'5-A'6 1.0 mA", reset_on=None)]
    out = []
    for rid, seed, kw, st in (("R1", 1, dict(bad_all="A'3", rail=("B'2", 40.0, 20.0), bursts=("H'2", [50.0, 120.0, 250.0]), seizure=("B", 150.0, 30.0)), None),
                              ("R2", 2, dict(bad_all="A'3", stim_rail=(["A'5", "A'6"], 201.0, 3.0)), stim)):
        d = write_seeg_record(root / "rec", rid, fs=FS, seconds=SEC, signal_uv=signal(seed, **kw), names=NAMES, stim=st, seed=seed)
        rec = SeegRecord(d)
        compute_quality(rec, root / "q" / rid)
        out.append((rec, Quality(root / "q" / rid)))
    return out


def spans_of(it, c, lo, hi, reason=None):
    return [s for s in it.spans.get(c, []) if s[1] > lo and s[0] < hi and (reason is None or reason in s[2].split(";"))]


def test_each_case_is_found_where_it_is_and_nothing_else(timeline):
    cfg = sc.defaults()
    (r1, q1), (r2, q2) = timeline
    a1, a2 = asx.assess_record(r1, q1, cfg), asx.assess_record(r2, q2, cfg)
    assert a1.bad_s("A'3") < 0.05 * SEC and a2.bad_s("A'3") < 0.05 * SEC  # (it fits neither neighbour all along: step ①'s question, not a bad stretch of ②)
    ctl = asx.timeline_correlation([asx.assess_correlation(r1, q1, cfg), asx.assess_correlation(r2, q2, cfg)], cfg)
    assert ctl["candidates"] == ["A'3"], ctl["candidates"]
    sat = spans_of(a1, "B'2", 0, SEC, "saturation")
    assert sat and abs(sat[0][0] - 40.0) < 0.01 and abs(sat[0][1] - 60.0) < 0.01  # to the sample
    assert a1.hard_s("B'2") == pytest.approx(20.0, abs=0.05)
    for a in (50.0, 120.0, 250.0):  # the short bursts, in their own second
        got = spans_of(a1, "H'2", a, a + 0.4, "burst")
        assert got and got[0][1] - got[0][0] <= 2.0, (a, a1.spans.get("H'2"))
    for c in NAMES:  # the seizure-like stretch: the whole shaft louder but correlated: NOT bad (nor its neighbours)
        if c[0] == "B" and c != "B'2":
            assert not spans_of(a1, c, 152.0, 178.0), (c, spans_of(a1, c, 150, 180))
    assert a1.assessed_s == pytest.approx(SEC, abs=0.01) and a2.assessed_s == pytest.approx(SEC - 11.0, abs=0.01)  # (the stimulation window, 1 s before to 5 s after, is not assessed)
    for c in ("A'5", "A'6"):  # saturated during the stimulation: not a fault
        assert not spans_of(a2, c, 199.0, 210.0) and a2.hard_s(c) == 0.0
    healthy = [c for c in NAMES if c not in ("A'3", "B'2", "H'2")]
    assert all(a1.bad_s(c) < 0.05 * SEC and a2.bad_s(c) < 0.05 * SEC for c in healthy), {c: (a1.bad_s(c), a2.bad_s(c)) for c in healthy}


def test_the_timeline_lists_only_what_is_bad_for_a_large_share(timeline):
    cfg = sc.defaults()
    items = [asx.assess_record(r, q, cfg) for r, q in timeline]
    tl = asx.timeline(items, cfg)
    rows = {r["name"]: r for r in tl["contacts"]}
    assert tl["candidates"] == [] and not rows["A'3"]["candidate"]  # (A'3: step ①'s)
    assert not rows["B'2"]["candidate"] and rows["B'2"]["hard_share"] == pytest.approx(20.0 / (2 * SEC - 11.0), rel=0.01)  # intermittent: its stretches are masked
    assert rows["B'2"]["reasons"]["saturation"] == pytest.approx(20.0, abs=0.05) and set(rows["B'2"]["per_record"]) == {"R1", "R2"}
    strict = sc.defaults()
    strict["contacts"]["hard_share_max"] = 0.01  # a stricter limit on hard faults takes B'2 in
    st = asx.timeline(items, strict)
    assert st["candidates"] == ["B'2"] and "硬故障" in next(r for r in st["contacts"] if r["name"] == "B'2")["why"]
    loose = sc.defaults()
    loose["contacts"]["bad_share_max"] = 0.03  # and a lower share limit too (its 20 s of 589)
    assert "坏时间" in next(r for r in asx.timeline(items, loose)["contacts"] if r["name"] == "B'2")["why"]
    # the person's choices: the candidates are suggestions only (nothing removed until ticked), the ticks, a record's own exceptions
    assert asx.removed_contacts(tl, cfg) == []
    cfg["contacts"].update(remove_bad=["A'3", "H'4"], exceptions={"R2": dict(keep=["A'3"], remove=["B'5"])})
    removed = asx.removed_contacts(tl, cfg)
    assert removed == ["A'3", "H'4"]
    assert asx.removed_in("R1", removed, cfg, NAMES) == ["A'3", "H'4"] and asx.removed_in("R2", removed, cfg, NAMES) == ["H'4", "B'5"]
    cfg["contacts"]["remove_bad"] = ["H'4"]
    assert asx.removed_contacts(tl, cfg) == ["H'4"]
    marks = asx.stretch_marks(items[0], ["A'3"])
    assert not any(m["channel"] == "A'3" for m in marks) and any(m["channel"] == "B'2" and "saturation" in m["reason"].split(";") for m in marks)


def test_thresholds_change_the_answer_at_once_and_the_key_follows_them(timeline):
    cfg = sc.defaults()
    (r1, q1), _ = timeline
    base = asx.assess_record(r1, q1, cfg)
    loose = sc.defaults()
    loose["quality"]["z_limit"] = 12.0
    loose["quality"]["jump_z"] = 20.0
    assert sum(base.bad_s(c) for c in NAMES) >= sum(asx.assess_record(r1, q1, loose).bad_s(c) for c in NAMES)
    assert asx.key(["a"], cfg) != asx.key(["a"], loose) and asx.key(["a"], cfg) != asx.key(["b"], cfg) and asx.key(["a"], cfg) == asx.key(["a"], sc.defaults())
    other = sc.defaults()
    other["stim"].update(handling="linear", scope="all")  # how stimulation is handled does not change what is assessed; its windows do
    assert asx.key(["a"], other) == asx.key(["a"], cfg)
    other["stim"]["margin_after_s"] = 8.0
    assert asx.key(["a"], other) != asx.key(["a"], cfg)
    again = asx.RecordAssessment.from_json(base.to_json())
    assert again.spans == base.spans and again.bad_s("A'3") == base.bad_s("A'3")


def test_a_good_end_contact_next_to_a_bad_one_is_not_blamed_for_it(tmp_path):
    """A'1 has one neighbour only (A'2). When A'2 fits no neighbour all along, A'1 fits no neighbour either: that is A'2's fault; step ① lists A'2 only, step ② neither."""
    d = write_seeg_record(tmp_path / "rec", "E1", fs=FS, seconds=120, signal_uv=signal(7, bad_all="A'2")[:, :int(120 * FS)], names=NAMES, seed=7)
    rec = SeegRecord(d)
    compute_quality(rec, tmp_path / "q")
    cfg = sc.defaults()
    q = Quality(tmp_path / "q")
    ctl = asx.timeline_correlation([asx.assess_correlation(rec, q, cfg)], cfg)
    assert ctl["candidates"] == ["A'2"], {r["name"]: r["corr_share"] for r in ctl["contacts"] if r["corr_share"] > 0}
    it = asx.assess_record(rec, q, cfg)
    assert asx.timeline([it], cfg)["candidates"] == [] and it.bad_s("A'1") < 0.05 * 120


def test_a_moment_when_most_contacts_fail_at_once_is_an_event_of_the_recording_not_of_the_contacts(tmp_path):
    x = signal(9)[:, :int(120 * FS)]
    x[:, int(10 * FS):int(12 * FS)] = 100.0  # every contact flat for 2 s (the amplifier, not the contacts)
    x[NAMES.index("B'4"), int(60 * FS):int(66 * FS)] = 77.0  # one contact flat for 6 s: its own fault
    rec = SeegRecord(write_seeg_record(tmp_path / "rec", "C1", fs=FS, seconds=120, signal_uv=x, names=NAMES, seed=9))
    compute_quality(rec, tmp_path / "q")
    it = asx.assess_record(rec, Quality(tmp_path / "q"), sc.defaults())
    assert len(it.common) == 1 and abs(it.common[0][0] - 10.0) < 0.05 and abs(it.common[0][1] - 12.0) < 0.05
    assert it.assessed_s == pytest.approx(118.0, abs=0.1) and all(not spans_of(it, c, 10.2, 11.8) for c in NAMES)  # no contact's own fault
    assert it.hard_s("B'4") == pytest.approx(6.0, abs=0.05)
    m = asx.stretch_marks(it, ["A'1"])
    common = [x for x in m if x["reason"] == "common"]
    assert len(common) == len(NAMES) - 1 and not any(x["channel"] == "A'1" for x in common)  # marked on every contact that stays, for step ④


def test_the_advanced_switch_makes_segments_that_fit_no_neighbour_bad_stretches_again(timeline, tmp_path):
    """``quality.nbcorr_stretch`` (off by default): the neighbour correlation is a vote of step ② again and enough on its own (reason ``nbcorr``), as before
    2026-12-07; the seizure-like shaft (louder, still correlated) stays good, and a good end contact next to a bad one is still not blamed."""
    cfg = sc.defaults()
    assert cfg["quality"]["nbcorr_stretch"] is False
    on = sc.defaults()
    on["quality"]["nbcorr_stretch"] = True
    (r1, q1), (r2, q2) = timeline
    off1, on1 = asx.assess_record(r1, q1, cfg), asx.assess_record(r1, q1, on)
    assert off1.bad_s("A'3") < 0.05 * SEC and on1.bad_s("A'3") > 0.8 * SEC  # (fits neither neighbour all along: now a bad stretch nearly everywhere)
    # (A'3 is also louder: the neighbour correlation is the vote that tips it -> "soft"; where it is the only evidence the reason is "nbcorr")
    assert on1.seconds["A'3"].get("soft", 0) + on1.seconds["A'3"].get("nbcorr", 0) > 0.8 * SEC and asx.REASON_TEXT["nbcorr"] == "与邻点不相关"
    for c in NAMES:  # (the seizure-like stretch stays good)
        if c[0] == "B" and c != "B'2":
            assert not spans_of(on1, c, 152.0, 178.0), (c, spans_of(on1, c, 150, 180))
    on2 = asx.assess_record(r2, q2, on)
    for c in ("A'5", "A'6"):  # (saturated during the stimulation: still not a fault)
        assert not spans_of(on2, c, 199.0, 210.0)
    tl = asx.timeline([on1, on2], on)
    assert tl["candidates"] == ["A'3"]  # (step ②'s suggestion now too, by its bad-time share)
    assert asx.key(["a"], on) != asx.key(["a"], cfg)  # (the switch is part of what step ② depends on)
    d = write_seeg_record(tmp_path / "rec", "E2", fs=FS, seconds=120, signal_uv=signal(7, bad_all="A'2")[:, :int(120 * FS)], names=NAMES, seed=7)
    rec = SeegRecord(d)
    compute_quality(rec, tmp_path / "q")
    it = asx.assess_record(rec, Quality(tmp_path / "q"), on)
    assert it.bad_s("A'2") > 0.8 * 120 and it.bad_s("A'1") < 0.05 * 120  # (A'1's only neighbour fits nobody: A'2's fault, not A'1's)


def test_with_the_switch_the_neighbour_correlation_alone_is_enough(tmp_path):
    """A contact of the usual amplitude and spectrum (another shaft's signal) that fits neither neighbour: no evidence but the neighbour correlation. Off: nothing
    in step ②; on: bad all along, reason ``nbcorr``; its neighbours are not blamed."""
    x = signal(3)[:, :int(120 * FS)]
    x[NAMES.index("B'3")] = x[NAMES.index("A'2")]
    d = write_seeg_record(tmp_path / "rec", "N1", fs=FS, seconds=120, signal_uv=x, names=NAMES, seed=3)
    rec = SeegRecord(d)
    compute_quality(rec, tmp_path / "q")
    q = Quality(tmp_path / "q")
    on = sc.defaults()
    on["quality"]["nbcorr_stretch"] = True
    assert asx.assess_record(rec, q, sc.defaults()).bad_s("B'3") == 0.0
    it = asx.assess_record(rec, q, on)
    assert it.seconds["B'3"]["nbcorr"] == pytest.approx(120.0) and it.bad_s("B'2") == 0.0 and it.bad_s("B'4") == 0.0
