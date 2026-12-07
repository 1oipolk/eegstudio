import numpy as np
import pytest

from eegstudio.ingest import extract as ex
from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.plan import confirm_all_defaults, survey
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.masks import annotated
from eegstudio.pipeline.runner import adc_limits, run_record, save_result
from eegstudio.ui.app import build_state, doctor_flags
from nkfile import EEG_LAYOUT, write_recording


def test_doctor_flags_follow_the_onset_rules():
    ev = [dict(text=t, time_seconds=float(i)) for i, t in enumerate(
        ["REC START", "Sezure--on", "EEGs  //", "EEGS end", "Ss", "SS", "ss", "Seizure-ON--3a", "EPC-END", "RF1前", "癫痫发作", "no seizure?", "EEG start", "Sa"])]
    got = {f.text for f in doctor_flags(ev)}
    assert {"Sezure--on", "EEGs  //", "Ss", "SS", "ss", "Seizure-ON--3a", "癫痫发作", "Sa"} <= got  # whole-token, case-insensitive: SS/ss also match (candidates)
    assert "EEGS end" not in got and "EPC-END" not in got  # an end word wins
    assert "REC START" not in got and "RF1前" not in got and "EEG start" not in got
    assert all(f.track == "doctor" and f.end is None and f.status == "pending" for f in doctor_flags(ev))  # candidates, flags without an end


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    d = tmp_path_factory.mktemp("viewer")
    write_recording(d / "src", "R1", EEG_LAYOUT, seed=8, fs=500, samples=500 * 120, events=(("REC START", "000000"), ("Sezure--on", "000100")))
    plan = survey(d / "src")
    confirm_all_defaults(plan, by="tester")
    rec = ScalpRecord(ex.extract_record(plan.records[0], plan, d / "rec", verify=False))
    names = list(CORE_19)
    gains = [next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names]
    cfg = make_config(names, processing=dict(reference="average"), repair=dict(interpolate=True))
    res = run_record(lambda a, b: rec.read_uv(a, b, names).astype(np.float64), rec.samples, 500, names, cfg, limits=adc_limits(gains))
    save_result(res, d / "proc")
    vm, steps = build_state(rec, d / "proc", d / "cache")
    return vm, steps, rec, res


def test_sources_follow_the_enabled_steps(state):
    vm, steps, rec, res = state
    assert [k for k, _ in steps] == ["S0", "S1", "S2", "S3", "S5", "S6", "S7"]  # ASR was off: no S4; average reference on: S5
    assert vm.names == CORE_19 and vm.duration == pytest.approx(120.0) and vm.pane_keys == ["S0", "S7"]
    assert [l.text for l in vm.labels] == ["Sezure--on"] and vm.labels[0].start == 60.0
    assert vm.masks_raw == annotated(res.fitted.masks) and len(vm.masks_final) == len(res.quality_masks)


def test_the_assembled_viewer_renders_raw_vs_final_and_a_step_on_demand(state):
    vm, _, _, _ = state
    pk = vm.render(500, 380)
    assert [p.title for p in pk.panes] == ["S0 原始", "S7 残余复检（最终）"] and all(p.notice == "" and len(p.layers) == 1 for p in pk.panes)
    vm.set_step(1, "S3")
    vm.jump_to(60.0, span=20.0)
    pk = vm.render(500, 380)
    assert pk.panes[1].notice == "正在计算…" and pk.needs == [] and {tag[0][1] for tag, _ in pk.jobs} == {"S3"}
    for _, fn in pk.jobs:  # (the step's pieces: what the viewer's worker makes)
        fn()
    pk = vm.render(500, 380)
    assert pk.panes[1].notice == "" and len(pk.panes[1].layers) == 1 and pk.needs == [] and pk.jobs == []
    vm.set_mode("diff")
    vm.set_step(0, "S2")
    vm.set_step(1, "S3")
    for k in ("S2", "S3"):
        vm.sources[k].prepare(*vm._margin_span(vm.vp(0).t0, vm.vp(0).t1))
    pk = vm.render(500, 380)
    assert [p.title for p in pk.panes] == ["S2 坏道置零/插值", "差值：S2 坏道置零/插值 − S3 高通 + 陷波"] and len(pk.panes[1].layers) == 1


def test_working_state_follows_the_working_parameters_without_any_result(state, tmp_path):
    from eegstudio.pipeline.runner import QcFit
    from eegstudio.ui.app import build_working_state
    from eegstudio.viewer_core.viewmodel import ViewModel
    vm, _, rec, res = state
    names = list(CORE_19)
    cfg = make_config(names, processing=dict(reference="average", notch_enabled=False), repair=dict(interpolate=True, enabled=False))
    fitted = type(res.fitted)(names, 500.0, cfg, res.fitted.masks, res.fitted.calibration, None)
    wvm, steps, raw = build_working_state(rec, fitted, tmp_path / "cache")
    assert [k for k, _ in steps] == ["S0", "S1", "S3", "S5", "S6"]  # repair is left out: no S2; ASR off: no S4; no final result: no S7
    assert wvm.pane_keys == ["S0", "S6"] and wvm.masks_raw == annotated(fitted.masks) and set(raw) == {"S0", "S1"}
    again, steps2, _ = build_working_state(rec, fitted, tmp_path / "cache", raw=raw)
    assert again.sources["S0"] is wvm.sources["S0"]  # the raw sources are reused, not rebuilt
    wvm.jump_to(60.0, span=20.0)
    wvm.set_step(1, "S3")
    pk = wvm.render(500, 380)
    for _, fn in pk.jobs:
        fn()
    assert wvm.render(500, 380).panes[1].notice == ""
