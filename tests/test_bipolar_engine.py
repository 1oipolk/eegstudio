"""reference = "bipolar": the pairs are made after the residual check, from the electrode signal (pipeline/montage.py)."""
import json

import numpy as np
import pytest

from eegstudio.pipeline import montage as mt
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.runner import Fitted, Pipeline, preview, run_record, save_result
from test_pipeline_golden import FS, NAMES, legacy_case_signal

CORE = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]


# ------------------------------------------------------------------------------------------------ the pairs
def test_parse_pairs_accepts_the_usual_separators_and_refuses_what_is_not_a_pair():
    assert mt.parse_pairs("Fp1-F3, F3-C3\nC3-P3; P3-O1  Fz-Cz") == ["Fp1-F3", "F3-C3", "C3-P3", "P3-O1", "Fz-Cz"]
    assert mt.parse_pairs(["Fp1-F3", "F3-C3"]) == ["Fp1-F3", "F3-C3"] and mt.parse_pairs("") == []
    assert mt.parse_pairs("Fp1 – F3, F3 - C3 ,C3 -P3") == ["Fp1-F3", "F3-C3", "C3-P3"]  # spaces around the dash are fine
    for bad, why in (("Fp1", "不是电极对"), ("Fp1-", "不是电极对"), ("Fp1-fp1", "同一个电极"), ("Fp1-F3 FP1-f3", "重复"), ("Fp1-F3-C3", "不是电极对")):
        with pytest.raises(ValueError, match=why):
            mt.parse_pairs(bad)


def test_presets_and_the_custom_list():
    assert mt.pairs_of(dict(bipolar_preset="banana")) == mt.DOUBLE_BANANA and len(mt.DOUBLE_BANANA) == 18
    assert len(mt.TCP) == 22 and mt.pairs_of(dict(bipolar_preset="tcp")) == mt.TCP
    assert mt.pairs_of(dict(bipolar_preset="custom", bipolar_pairs=["Fp1-Cz", "T3-T4"])) == ["Fp1-Cz", "T3-T4"]
    assert mt.pairs_of(dict(bipolar_preset="custom", bipolar_pairs="Fp1-Cz T3-T4")) == ["Fp1-Cz", "T3-T4"]
    with pytest.raises(ValueError, match="preset"):
        mt.pairs_of(dict(bipolar_preset="nope"))
    # the presets agree with the models: DINO-EEG's TCP pairs (upper case there) and the viewer's double banana
    from eegstudio.detectors.dino_eeg import TCP_PAIRS
    from eegstudio.viewer_core.display import DOUBLE_BANANA as viewer_banana
    assert [f"{a}-{b}".upper() for a, b in TCP_PAIRS] == [p.upper() for p in mt.TCP] and viewer_banana == mt.DOUBLE_BANANA


def test_build_drops_pairs_with_a_missing_electrode_and_lists_the_unused_ones():
    p = mt.build(mt.DOUBLE_BANANA, ["Fp1", "F3", "C3", "Fp2", "F4", "EKG", "t3"])
    assert p.names == ["Fp1-F3", "F3-C3", "Fp2-F4"] and p.matrix.shape == (3, 7)
    assert p.matrix[0].tolist() == [1, -1, 0, 0, 0, 0, 0] and p.matrix[2].tolist() == [0, 0, 0, 1, -1, 0, 0]
    assert p.unused == ["EKG", "t3"]  # (t3 would pair with F7 / T5, which are not there)
    dropped = dict(p.dropped_pairs)
    assert dropped["C3-P3"] == ["P3"] and dropped["Fp1-F7"] == ["F7"] and dropped["F7-T3"] == ["F7"] and len(p.dropped_pairs) == 15
    low = mt.build(["FP1-f3"], ["fp1", "F3"])  # case does not matter; the pair keeps the spelling it was asked for
    assert low.names == ["FP1-f3"] and low.matrix.tolist() == [[1.0, -1.0]]
    none = mt.build(["A1-T3"], ["Fp1"])
    assert none.names == [] and none.matrix.shape == (0, 1) and none.unused == ["Fp1"]


def test_apply_subtracts_and_keeps_the_dtype_and_nan():
    p = mt.build(["Fp1-F3", "F3-C3"], ["Fp1", "F3", "C3"])
    x = np.array([[1.0, 2.0, 3.0], [10.0, 20.0, 30.0], [100.0, 200.0, 300.0]], np.float32)
    y = p.apply(x)
    assert y.dtype == np.float32 and y.tolist() == [[-9.0, -18.0, -27.0], [-90.0, -180.0, -270.0]]
    x[1, 1] = np.nan  # F3 is NaN at one sample: both pairs that use it are NaN there
    y = p.apply(x)
    assert np.isnan(y[:, 1]).all() and np.isfinite(y[:, [0, 2]]).all()
    assert p.apply(np.arange(6).reshape(3, 2)).dtype == np.float64  # integers come out as floats
    assert mt.pairing_of(make_config(NAMES), NAMES) is None and mt.output_names(make_config(NAMES), NAMES) == NAMES


def test_a_pair_is_masked_wherever_either_electrode_is():
    rows = ["Fp1-F3", "F3-C3", "Fp2-F4"]
    masks = [dict(channel="F3", start=1.0, end=2.0, status="invalid"), dict(channel="Fp2", start=5.0, end=6.0, status="suspect"), dict(channel="Cz", start=0.0, end=1.0, status="invalid")]
    got = mt.pair_masks(masks, rows)
    assert sorted((m["channel"], m["start"]) for m in got) == [("F3-C3", 1.0), ("Fp1-F3", 1.0), ("Fp2-F4", 5.0)] and all(m["derived_from"] in ("F3", "Fp2") for m in got)
    assert mt.pair_masks(masks, ["Fp1", "F3"]) == [masks[0]]  # electrode rows keep the electrodes' own masks
    assert mt.split_pair("Fp1-F3") == ("Fp1", "F3") and mt.split_pair("Fp1") is None


# ------------------------------------------------------------------------------------------------ the engine
def cfg(reference, **repair):
    extra = dict(bipolar_preset="custom", bipolar_pairs=["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"]) if reference == "bipolar" else {}
    return make_config(NAMES, repair=dict(asr_calibration_seconds=10, asr_cutoff=3., **repair), processing=dict(reference=reference, **extra))


def run(x, c, **kw):
    return run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, c, **kw)


@pytest.fixture(scope="module")
def signal():
    return legacy_case_signal()


@pytest.mark.parametrize("repair", [dict(), dict(interpolate=True), dict(interpolate=True, asr=True)])
@pytest.mark.parametrize("protect", [False, True])
def test_the_pairs_are_exactly_the_pairs_of_the_signal_a_preserve_run_makes(signal, repair, protect):
    """The chain up to the residual check is the same for both references (the pairs are made from its end), and the low-pass, the decimation and the pairing are linear:
    S5, S6 and the final signal of a bipolar run are the pairing matrix times those of a run that keeps the reference."""
    keys = ("S5", "S6")
    base = run(signal, cfg("preserve", **repair), taps=keys, protect_residual=protect)
    bip = run(signal, cfg("bipolar", **repair), taps=keys, protect_residual=protect)
    pairing = mt.pairing_of(cfg("bipolar"), NAMES)
    assert pairing.names == ["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"] and bip.fitted.output_names == pairing.names and bip.fitted.names == NAMES
    assert bip.signal.shape == (4, 25000) and bip.signal.dtype == np.float32 and base.signal.shape == (6, 25000)
    for k in keys:
        want = pairing.matrix.astype(np.float64) @ base.taps[k]
        assert bip.taps[k].shape == want.shape and np.array_equal(bip.taps[k], want), k
    assert np.array_equal(bip.signal, (pairing.matrix.astype(np.float64) @ base.signal.astype(np.float64)).astype(np.float32))
    # everything else is the electrodes' own: the quality masks and the residual rows are the same, per electrode
    assert bip.quality_masks == base.quality_masks and bip.fitted.masks == base.fitted.masks and len(bip.residual_rows) == len(base.residual_rows)
    assert {m["channel"] for m in bip.quality_masks} <= set(NAMES)


def test_the_report_says_where_and_how_the_pairs_were_made(signal):
    res = run(signal, cfg("bipolar"))
    d = res.report["reference_derivation"]
    assert d["kind"] == "bipolar" and d["pairs"] == ["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"] and d["residual_check_on"] == "electrodes" and "residual check" in d["made"]
    assert d["preset"] == "custom" and d["unused_electrodes"] == [] and d["dropped_pairs"] == []
    assert run(signal, cfg("preserve")).report["reference_derivation"] is None
    res_banana = run(signal, make_config(NAMES, repair=dict(asr_calibration_seconds=10), processing=dict(reference="bipolar")))  # the default preset on 6 electrodes
    d = res_banana.report["reference_derivation"]
    assert d["pairs"] == ["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"] and len(d["dropped_pairs"]) == 14 and d["unused_electrodes"] == []


def test_the_fitted_state_carries_the_output_rows_and_an_old_result_has_the_electrodes(signal, tmp_path):
    res = run(signal, cfg("bipolar"))
    save_result(res, tmp_path)
    saved = json.loads((tmp_path / "fitted.json").read_text(encoding="utf-8"))
    assert saved["output_names"] == res.fitted.output_names and np.load(tmp_path / "processed.npy").shape[0] == 4
    back = Fitted.from_json(saved)
    assert back.rows == ["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"] and back.names == NAMES
    saved.pop("output_names")  # a table without the field (a working table of the session): what its configuration makes
    assert Fitted.from_json(saved).rows == ["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"]
    plain = run(signal, cfg("preserve"))
    assert plain.fitted.output_names is None and plain.fitted.rows == NAMES and plain.fitted.to_json()["output_names"] is None
    old = plain.fitted.to_json()
    old.pop("output_names")  # a result of before the pairs existed
    assert Fitted.from_json(old).rows == NAMES and Fitted.from_json(old).output_names is None


def test_an_on_demand_preview_of_the_pair_snapshots_matches_the_electrodes(signal):
    base = run(signal, cfg("preserve", interpolate=True), taps=("S1",))
    bip = run(signal, cfg("bipolar", interpolate=True), taps=("S1",))
    read = lambda a, b: signal[:, a:b]
    pairing = mt.pairing_of(cfg("bipolar"), NAMES)
    p_base = preview(read, signal.shape[1], base.fitted, 40.0, 42.0, keys=("S5", "S6"))
    p_bip = preview(read, signal.shape[1], bip.fitted, 40.0, 42.0, keys=("S5", "S6"))
    for k in ("S5", "S6"):
        assert p_bip[k].shape[0] == 4 and np.array_equal(p_bip[k], pairing.matrix.astype(np.float64) @ p_base[k]), k
    other = preview(read, signal.shape[1], bip.fitted, 40.0, 42.0, keys=("S3",))  # before the reference: electrodes
    assert other["S3"].shape[0] == 6


def test_a_bipolar_run_needs_the_default_order_and_at_least_one_usable_pair():
    c = cfg("bipolar")
    c["processing"]["order"] = ["reref", "repair", "hp_notch", "asr"]
    with pytest.raises(ValueError, match="默认的步骤顺序"):
        Pipeline(FS, NAMES, c, [], [])
    c = make_config(NAMES, processing=dict(reference="bipolar", bipolar_preset="custom", bipolar_pairs=["A1-T3", "Cz-Pz"]))
    with pytest.raises(ValueError, match="没有一对能用"):
        Pipeline(FS, NAMES, c, [], [])
    with pytest.raises(ValueError):
        make_config(NAMES, processing=dict(reference="linked_ears"))
    assert make_config(NAMES, processing=dict(reference="bipolar"))["processing"]["bipolar_preset"] == "banana"
