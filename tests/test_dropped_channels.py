"""The person's choice, made at the repair step (S2): electrodes not trusted for the whole record (``repair.dropped_channels``).

Since 2026-12-09 their rows STAY in every stage, the result and the export (the same 19 rows, or the preset's pairs, for every record and person), with a whole-record mask
``invalid / dropped``; what the rows carry is ``repair.dropped_fill`` (their own filtered signal | the others interpolated | zero). Nothing else leans on them: not in the
mean of the average reference, no interpolation donor, no ASR."""
import json

import numpy as np
import pytest

from eegstudio.pipeline import cards
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.engine.repair import spatial_weights
from eegstudio.pipeline.montage import dropped_masks, kept_names, output_names, stage_names
from eegstudio.pipeline.runner import Fitted, preview, run_record

FS = 500
NAMES = ["Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4"]


def data(seconds=40, seed=0):
    return np.random.default_rng(seed).normal(0, 10.0, (len(NAMES), seconds * FS))


def run(x, names=NAMES, taps=(), **repair):
    proc = repair.pop("processing", {})
    cfg = make_config(names, repair=repair, processing=proc)
    return run_record(lambda a, b: x[:, a:b], x.shape[1], FS, names, cfg, taps=taps), cfg


def test_every_stage_keeps_every_row_and_the_dropped_ones_are_only_not_trusted():
    cfg = make_config(NAMES, repair=dict(dropped_channels=["c3", "P4"]))  # (any case)
    assert kept_names(cfg, NAMES) == ["Fp1", "Fp2", "F3", "F4", "C4", "P3"]  # (what the steps after the repair lean on)
    for k in ("S1", "S2", "S3", "S4", "S5", "S6", "S7"):
        assert stage_names(cfg, NAMES, k) == NAMES
    assert output_names(cfg, NAMES) == NAMES == output_names(make_config(NAMES), NAMES)  # the same rows with or without the choice
    m = dropped_masks(cfg, NAMES, 40.0)
    assert [(d["channel"], d["start"], d["end"], d["status"], d["reason"]) for d in m] == [("C3", 0.0, 40.0, "invalid", "dropped"), ("P4", 0.0, 40.0, "invalid", "dropped")]
    assert kept_names(make_config(NAMES, repair=dict(dropped_channels=NAMES[:7])), NAMES) == NAMES  # fewer than two left: nothing is left out (the card refuses it)


@pytest.mark.parametrize("fill", ["filtered", "interpolate", "zero"])
def test_the_result_has_every_row_masked_as_a_whole_and_filled_as_the_table_says(fill):
    x = data()
    res, cfg = run(x, taps=("S2", "S3", "S6"), dropped_channels=["C3"], dropped_fill=fill)
    i = NAMES.index("C3")
    assert res.signal.shape[0] == 8 and res.fitted.rows == NAMES and res.fitted.output_names is None
    assert res.taps["S2"].shape[0] == res.taps["S3"].shape[0] == res.taps["S6"].shape[0] == 8
    whole = [m for m in res.quality_masks if m["channel"] == "C3" and m["reason"] == "dropped"]
    assert len(whole) == 1 and whole[0]["status"] == "invalid" and whole[0]["start"] == 0.0 and whole[0]["end"] == pytest.approx(x.shape[1] / FS)
    assert res.report["dropped"] == dict(channels=["C3"], fill=fill, fill_used=fill, asr_applied=None)
    plain, _ = run(x)  # (the same record, nothing dropped: the other rows are the same with the default "preserve" reference)
    others = [j for j in range(8) if j != i]
    np.testing.assert_allclose(res.signal[others], plain.signal[others], atol=1e-4)
    if fill == "filtered":
        # its own signal through the same filters; (its own masks no longer repair it: in the plain run C3 is zeroed for its first 2 s, the two differ until the
        # filters settle after that)
        late = int(10.0 * FS / 2)
        np.testing.assert_allclose(res.signal[i, late:], plain.signal[i, late:], atol=1e-4)
    elif fill == "zero":
        assert not np.any(res.signal[i]) and not np.any(res.taps["S3"][i])
    else:
        w = spatial_weights(NAMES, np.array([n == "C3" for n in NAMES]), dict(cfg["repair"], interpolation_max_bad=1))[i]
        np.testing.assert_allclose(res.signal[i], w @ res.signal, atol=1e-4)  # the electrodes that go on, inverse squared distance
        assert w[i] == 0 and w.sum() == pytest.approx(1.0)
    again = Fitted.from_json(res.fitted.to_json())
    assert again.rows == NAMES


def test_they_are_not_in_the_mean_of_the_average_reference():
    x = data()
    x[4] += 3000.0 * np.sin(np.arange(x.shape[1]) / 40.0)  # C3: a large swing of its own
    mean_ref = dict(processing=dict(reference="average"))
    kept, _ = run(x, dropped_channels=["C3"], **mean_ref)
    without = np.delete(x, 4, axis=0)
    names7 = [n for n in NAMES if n != "C3"]
    reference, _ = run(without, names7, **mean_ref)  # the other rows: the same signal as if C3 had never been recorded
    assert kept.signal.shape[0] == 8
    assert np.allclose(np.delete(kept.signal, 4, axis=0), reference.signal, atol=1e-3)
    with_it, _ = run(x, **mean_ref)
    assert np.abs(with_it.signal[0]).max() > 5 * np.abs(kept.signal[0]).max()  # (kept in the mean it would have been in every channel)
    assert np.abs(kept.signal[4]).max() > 1000  # (its own row: its swing, minus the mean of the others)


def test_a_dropped_electrode_takes_no_place_of_the_interpolation_limit():
    """Two electrodes dropped and a third bad for a while: the bad one is still interpolated (interpolation_max_bad = 2 counts the bad ones, not the dropped ones)."""
    x = data(60)
    x[NAMES.index("F4"), 20 * FS:30 * FS] = 0.0  # flat
    cfg = make_config(NAMES, repair=dict(dropped_channels=["C3", "P4"]))
    qc_masks = [dict(channel="F4", start=20.0, end=30.0, reason="flat", status="invalid")]
    from eegstudio.pipeline.runner import QcFit
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, qc=QcFit(qc_masks, [], [], None))
    acts = [a for a in res.report["actions"] if "F4" in a.get("channels", [])]
    assert acts and all(a["reason"] == "spatial_idw" for a in acts)
    assert res.report["seconds"]["interpolated"] == pytest.approx(10.0, abs=1.0) and res.report["seconds"]["masked_placeholder"] == 0.0


def test_a_bipolar_run_keeps_the_presets_pairs_and_masks_the_ones_of_a_dropped_electrode():
    x = data()
    proc = dict(reference="bipolar", bipolar_preset="custom", bipolar_pairs=["Fp1-F3", "F3-C3", "C3-P3", "F4-C4"])
    res, cfg = run(x, processing=proc, dropped_channels=["C3"])
    assert res.fitted.rows == ["Fp1-F3", "F3-C3", "C3-P3", "F4-C4"] and res.signal.shape[0] == 4  # the same pairs as without the choice
    plain, _ = run(x, processing=proc)
    assert plain.fitted.rows == res.fitted.rows
    from eegstudio.pipeline.montage import pair_masks
    masked = {m["channel"] for m in pair_masks(res.quality_masks, res.fitted.rows) if m["reason"] == "dropped"}
    assert masked == {"F3-C3", "C3-P3"}


def test_the_preview_and_the_stage_sources_have_every_row():
    from eegstudio.viewer_core.source import StepSource
    x = data(60)
    res, cfg = run(x, dropped_channels=["C3"], dropped_fill="zero")
    for key in ("S2", "S3", "S6"):
        out = preview(lambda a, b: x[:, a:b], x.shape[1], res.fitted, 10.0, 20.0, keys=(key,))[key]
        assert out.shape[0] == 8
        assert len(StepSource(key, lambda a, b: x[:, a:b], x.shape[1], res.fitted).names) == 8
        if key != "S2":
            assert not np.any(out[NAMES.index("C3")])  # (from S3 on: as the table says)


def test_the_card_reads_and_writes_the_list_as_text_and_the_table_is_checked():
    cfg = make_config(NAMES)
    card = {p.key: p for p in cards.CARD_BY_NAME["repair"].params}
    assert card["repair.dropped_channels"].kind == "channels" and not card["repair.dropped_channels"].advanced
    assert card["repair.dropped_fill"].kind == "choice" and card["repair.dropped_fill"].choices == ("filtered", "interpolate", "zero") and cfg["repair"]["dropped_fill"] == "filtered"
    assert [cards.CHOICE_LABELS[c] for c in card["repair.dropped_fill"].choices] == ["原信号照常滤波", "用其余通道插值", "置零"]
    cards.set_value(cfg, "repair.dropped_channels", "C3, t3\nC3 Pz")
    assert cfg["repair"]["dropped_channels"] == ["C3", "t3", "Pz"] and cards.get_value(cfg, "repair.dropped_channels") == "C3, t3, Pz"
    with pytest.raises(ValueError):
        cards.set_value(cfg, "repair.dropped_channels", "C3 / T3")
    texts = [i.text for i in cards.validate(cfg, 500.0, 100000, len(NAMES), NAMES) if i.card == "repair"]
    assert any("t3" in t and "不在" in t for t in texts) and any("Pz" in t for t in texts)  # names the record does not have are said, not an error
    cards.set_value(cfg, "repair.dropped_channels", ", ".join(NAMES[:7]))
    assert any(i.level == "error" and i.card == "repair" for i in cards.validate(cfg, 500.0, 100000, len(NAMES), NAMES))
    cards.set_value(cfg, "repair.dropped_channels", ", ".join(NAMES[:5]))
    cfg["repair"]["dropped_fill"] = "interpolate"
    assert any(i.level == "warning" and "置零" in i.text for i in cards.validate(cfg, 500.0, 100000, len(NAMES), NAMES) if i.card == "repair")  # (3 left < 4 donors)
    assert cards.signature(make_config(NAMES), "repair") != cards.signature(make_config(NAMES, repair=dict(dropped_channels=["C3"])), "repair")  # another choice: S2 is not the same
    a, b = (make_config(NAMES, repair=dict(dropped_channels=["C3"], dropped_fill=f)) for f in ("filtered", "zero"))
    assert cards.signature(a, "repair") != cards.signature(b, "repair")


def test_with_asr_on_a_dropped_electrode_turns_asr_off_and_the_report_says_so():
    x = data(120)
    res, _ = run(x, dropped_channels=["C3"], asr=True, asr_calibration_seconds=20)
    assert res.report["dropped"]["asr_applied"] is False and res.report["seconds"].get("asr_reconstructed", 0.0) == 0.0


# ------------------------------------------------------------------------------------------------ through the group, the stored result, the timeline and the export
def test_a_dropped_channel_goes_through_the_group_the_result_the_timeline_and_the_export(tmp_path):
    from eegstudio.export import export_records
    from eegstudio.ingest.channels import CORE_19
    from eegstudio.pipeline.group import GroupSession as Group
    from eegstudio.project import Project
    from eegstudio.ui.timeline_state import build_timeline_state
    from test_project import make_record
    recs = tmp_path / "records"
    make_record(recs, "E2", "eeg_only", 500, 60, "pat_a", "2025-01-01T08:01:40", seed=3)
    make_record(recs, "E0", "eeg_only", 500, 100, "pat_a", "2025-01-01T08:00:00", seed=1)
    project = Project(recs, tmp_path / "work")
    g = Group(project, jobs=1)
    assert g.set_value("repair.dropped_channels", "C3, Nope") == ""  # (a name no record has is said as a warning, not refused)
    assert all(s.cfg["repair"]["dropped_channels"] == ["C3", "Nope"] for s in g.sessions)
    info = g.run()
    assert info["records"] == 2 and info["failed"] == []
    for s in g.sessions:
        assert s.final_rows() == list(CORE_19) and s.state() == "fresh"
        assert np.load(s.result_dir / "processed.npy", mmap_mode="r").shape[0] == len(CORE_19)
    got = build_timeline_state(project, "E0")
    vm = got["vm"]
    for key in ("S0", "S2", "S3", "S6", "S7"):
        if key in vm.sources:
            assert vm.sources[key].names == list(CORE_19), key
    t0 = got["timeline"].segments[0].offset + 20.0
    assert np.isfinite(vm.sources["S7"].window(t0, t0 + 2.0)).all() and vm.sources["S7"].window(t0, t0 + 2.0).shape[0] == len(CORE_19)
    out = tmp_path / "export"
    summary = export_records(project, ["E0", "E2"], out, "npz")
    for r in summary["records"]:
        assert r["channels"] == list(CORE_19) and r["channels_left_out"] == []
        assert r["channels_dropped"]["channels"] == ["C3"] and r["channels_dropped"]["fill"] == "filtered"
        z = np.load(out / f"{r['id']}.npz")
        rows = [str(x) for x in z["mask_reason"]]
        i = list(CORE_19).index("C3")
        assert any(rs == "dropped" and int(c) == i and z["mask_start"][k] == 0.0 for k, (rs, c) in enumerate(zip(rows, z["mask_channel"])))
    assert json.loads((out / "export.json").read_text(encoding="utf-8"))["records"][0]["channels_dropped"]["channels"] == ["C3"]


def test_a_result_made_before_the_rows_stayed_is_stale(tmp_path):
    """A result stored when the dropped electrodes were left out has fewer rows than the table makes now: it is not "fresh" (run again to get the 19 rows)."""
    from eegstudio.pipeline.group import GroupSession as Group
    from eegstudio.project import Project
    from test_project import make_record
    recs = tmp_path / "records"
    make_record(recs, "E0", "eeg_only", 500, 60, "pat_a", "2025-01-01T08:00:00", seed=1)
    project = Project(recs, tmp_path / "work")
    g = Group(project, jobs=1)
    g.set_value("repair.dropped_channels", "C3")
    g.run()
    s = g.sessions[0]
    assert s.state() == "fresh"
    f = s.result_dir / "fitted.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d["output_names"] = [n for n in d["names"] if n != "C3"]  # (what a run before 2026-12-09 stored)
    f.write_text(json.dumps(d), encoding="utf-8")
    s._fit_cache = None
    assert s.state() == "stale"
