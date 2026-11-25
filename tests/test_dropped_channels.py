"""The person's choice, made at the repair step (S2): electrodes that do not go on to the steps after it."""
import numpy as np
import pytest

from eegstudio.pipeline import cards
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.montage import kept_names, output_names, stage_names
from eegstudio.pipeline.runner import Fitted, preview, run_record

FS = 500
NAMES = ["Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4"]


def data(seconds=40, seed=0):
    return np.random.default_rng(seed).normal(0, 10.0, (len(NAMES), seconds * FS))


def run(x, names=NAMES, taps=(), **repair):
    proc = repair.pop("processing", {})
    cfg = make_config(names, repair=repair, processing=proc)
    return run_record(lambda a, b: x[:, a:b], x.shape[1], FS, names, cfg, taps=taps), cfg


def test_the_rows_of_every_stage_follow_the_choice():
    cfg = make_config(NAMES, repair=dict(dropped_channels=["c3", "P4"]))  # (any case)
    assert kept_names(cfg, NAMES) == ["Fp1", "Fp2", "F3", "F4", "C4", "P3"]
    assert stage_names(cfg, NAMES, "S1") == stage_names(cfg, NAMES, "S2") == NAMES  # the choice is made at S2: it still has every electrode
    for k in ("S3", "S4", "S5", "S6", "S7"):
        assert stage_names(cfg, NAMES, k) == kept_names(cfg, NAMES)
    assert output_names(cfg, NAMES) == kept_names(cfg, NAMES)
    assert kept_names(make_config(NAMES, repair=dict(dropped_channels=NAMES[:7])), NAMES) == NAMES  # fewer than two left: nothing is left out (the card refuses it)
    assert stage_names(make_config(NAMES), NAMES, "S6") == NAMES


def test_the_result_and_the_snapshots_leave_them_out():
    x = data()
    res, cfg = run(x, taps=("S2", "S3", "S6"), dropped_channels=["C3"])
    assert res.signal.shape[0] == 7 and res.fitted.rows == [n for n in NAMES if n != "C3"] and res.fitted.names == NAMES
    assert res.taps["S2"].shape[0] == 8 and res.taps["S3"].shape[0] == 7 and res.taps["S6"].shape[0] == 7
    assert {m["channel"] for m in res.quality_masks} <= set(NAMES) - {"C3"}  # the final masks are of the rows that exist
    again = Fitted.from_json(res.fitted.to_json())
    assert again.rows == res.fitted.rows


def test_they_are_not_in_the_mean_of_the_average_reference():
    x = data()
    x[4] += 3000.0 * np.sin(np.arange(x.shape[1]) / 40.0)  # C3: a large swing of its own
    mean_ref = dict(processing=dict(reference="average"))
    kept, _ = run(x, dropped_channels=["C3"], **mean_ref)
    without = np.delete(x, 4, axis=0)
    names18 = [n for n in NAMES if n != "C3"]
    reference, _ = run(without, names18, **mean_ref)  # the same signal as if C3 had never been recorded
    assert kept.signal.shape == reference.signal.shape
    assert np.allclose(kept.signal, reference.signal, atol=1e-3)
    with_it, _ = run(x, **mean_ref)
    assert np.abs(with_it.signal[0]).max() > 5 * np.abs(kept.signal[0]).max()  # (kept in the mean it would have been in every channel)


def test_a_bipolar_run_makes_its_pairs_from_the_electrodes_that_go_on():
    x = data()
    proc = dict(reference="bipolar", bipolar_preset="custom", bipolar_pairs=["Fp1-F3", "F3-C3", "C3-P3", "F4-C4"])
    res, cfg = run(x, processing=proc, dropped_channels=["C3"])
    assert res.fitted.rows == ["Fp1-F3", "F4-C4"]  # the pairs that need C3 are gone with it
    assert res.signal.shape[0] == 2


def test_the_preview_and_the_stage_sources_have_the_rows_of_their_stage():
    from eegstudio.viewer_core.source import StepSource
    x = data(60)
    res, cfg = run(x, dropped_channels=["C3"])
    for key, n in (("S2", 8), ("S3", 7), ("S6", 7)):
        out = preview(lambda a, b: x[:, a:b], x.shape[1], res.fitted, 10.0, 20.0, keys=(key,))[key]
        assert out.shape[0] == n
        assert len(StepSource(key, lambda a, b: x[:, a:b], x.shape[1], res.fitted).names) == n


def test_the_card_reads_and_writes_the_list_as_text_and_the_table_is_checked():
    cfg = make_config(NAMES)
    card = {p.key: p for p in cards.CARD_BY_NAME["repair"].params}
    assert card["repair.dropped_channels"].kind == "channels" and not card["repair.dropped_channels"].advanced
    cards.set_value(cfg, "repair.dropped_channels", "C3, t3\nC3 Pz")
    assert cfg["repair"]["dropped_channels"] == ["C3", "t3", "Pz"] and cards.get_value(cfg, "repair.dropped_channels") == "C3, t3, Pz"
    with pytest.raises(ValueError):
        cards.set_value(cfg, "repair.dropped_channels", "C3 / T3")
    texts = [i.text for i in cards.validate(cfg, 500.0, 100000, len(NAMES), NAMES) if i.card == "repair"]
    assert any("t3" in t and "不在" in t for t in texts) and any("Pz" in t for t in texts)  # names the record does not have are said, not an error
    cards.set_value(cfg, "repair.dropped_channels", ", ".join(NAMES[:7]))
    assert any(i.level == "error" and i.card == "repair" for i in cards.validate(cfg, 500.0, 100000, len(NAMES), NAMES))
    assert cards.signature(make_config(NAMES), "repair") != cards.signature(make_config(NAMES, repair=dict(dropped_channels=["C3"])), "repair")  # another choice: S2 is not the same


# ------------------------------------------------------------------------------------------------ through the group, the stored result and the timeline
def test_a_dropped_channel_goes_through_the_group_the_result_and_the_timeline(tmp_path):
    from eegstudio.ingest.channels import CORE_19
    from eegstudio.pipeline.group import GroupSession
    from eegstudio.project import Project
    from eegstudio.ui.timeline_state import build_timeline_state
    from test_project import make_record
    recs = tmp_path / "records"
    make_record(recs, "E2", "eeg_only", 500, 60, "pat_a", "2025-01-01T08:01:40", seed=3)
    make_record(recs, "E0", "eeg_only", 500, 100, "pat_a", "2025-01-01T08:00:00", seed=1)
    project = Project(recs, tmp_path / "work")
    from eegstudio.pipeline.group import GroupSession as Group
    g = Group(project, jobs=1)
    assert g.set_value("repair.dropped_channels", "C3, Nope") == ""  # (a name no record has is said as a warning, not refused)
    assert all(s.cfg["repair"]["dropped_channels"] == ["C3", "Nope"] for s in g.sessions)
    info = g.run()
    assert info["records"] == 2 and info["failed"] == []
    for s in g.sessions:
        assert "C3" not in s.final_rows() and len(s.final_rows()) == len(CORE_19) - 1
        assert np.load(s.result_dir / "processed.npy", mmap_mode="r").shape[0] == len(CORE_19) - 1
    got = build_timeline_state(project, "E0")
    vm = got["vm"]
    assert "C3" in vm.sources["S0"].names and "C3" in vm.sources["S2"].names  # the raw signal and the repair still have it
    for key in ("S3", "S6", "S7"):
        if key in vm.sources:
            assert "C3" not in vm.sources[key].names and len(vm.sources[key].names) == len(CORE_19) - 1, key
    t0 = got["timeline"].segments[0].offset + 20.0
    assert np.isfinite(vm.sources["S7"].window(t0, t0 + 2.0)).all() and vm.sources["S7"].window(t0, t0 + 2.0).shape[0] == len(CORE_19) - 1
