"""Stages in different references, and stages whose rows are not the same (electrodes | bipolar pairs): what the viewer offers and shows for each pane."""
import sys

import numpy as np
import pytest

from eegstudio.pipeline.config import defaults
from eegstudio.viewer_core import reference as ref
from eegstudio.viewer_core.analysis_view import Analyzer
from eegstudio.viewer_core.display import DOUBLE_BANANA, apply_montage, montage_matrix
from eegstudio.viewer_core.source import ArraySource
from eegstudio.viewer_core.timeline import Timeline, TimelineSource
from eegstudio.viewer_core.viewmodel import ViewModel

CH = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]
FS = 250.0
SECONDS = 60


def signal(seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(SECONDS * FS)) / FS
    x = np.array([20 * np.sin(2 * np.pi * (6 + 0.5 * i) * t) for i in range(len(CH))]) + rng.normal(0, 1.0, (len(CH), t.size))
    return x.astype(np.float32)


def pairs_of(x):
    names, m = montage_matrix("bipolar", CH)
    return names, apply_montage(x, m).astype(np.float32)


def make_vm(extra_reference=None):
    """S0 raw (electrodes, system reference) | S5 bipolar pairs (``reference="bipolar"``) | S4 average-referenced electrodes."""
    x = signal()
    pair_names, p = pairs_of(x)
    avg = (x - x.mean(axis=0, keepdims=True)).astype(np.float32)
    srcs = {"S0": ArraySource("S0", "原始", CH, FS, x), "S4": ArraySource("S4", "平均", CH, FS, avg, reference="average"),
            "S5": ArraySource("S5", "双极", pair_names, FS, p, reference="bipolar")}
    m = ViewModel(srcs, CH, float(SECONDS))
    m.gain_mode = "fixed"
    m.jump_to(30.0, span=10.0)
    return m, x, avg, pair_names


# ------------------------------------------------------------------------------------------------ the rules
def test_which_montages_make_sense_for_each_reference():
    assert ref.allowed_montages("system") == ("as_recorded", "average", "bipolar", "ica", "ica_clean")
    for r in ("average", "robust"):  # a common reference cancels in a pair: pairs stay possible, averaging again is pointless
        assert "bipolar" in ref.allowed_montages(r) and "average" not in ref.allowed_montages(r) and "ica" in ref.allowed_montages(r)
    assert ref.allowed_montages("bipolar") == ("as_recorded", "ica", "ica_clean")
    assert ref.why_not("system", "average") == "" and "电极对" in ref.why_not("bipolar", "average") and "平均参考" in ref.why_not("average", "average")
    assert ref.allowed_montages("nonsense") == ref.allowed_montages("system")


def test_the_reference_of_a_snapshot_follows_the_reference_step_and_the_order():
    cfg = defaults()
    assert {k: ref.snapshot_reference(k, cfg) for k in ("S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7")} == dict.fromkeys(("S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7"), "system")
    for mode, kind in (("average", "average"), ("robust", "robust"), ("bipolar", "bipolar")):
        cfg["processing"]["reference"] = mode
        got = {k: ref.snapshot_reference(k, cfg) for k in ("S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7")}
        assert [got[k] for k in ("S0", "S1", "S2", "S3", "S4")] == ["system"] * 5 and [got[k] for k in ("S5", "S6", "S7")] == [kind] * 3
    cfg["processing"]["reference"] = "average"
    cfg["processing"]["order"] = ["reref", "repair", "hp_notch", "asr"]  # the reference first: every snapshot from S2 on carries it (S5 is the step's own key)
    assert [ref.snapshot_reference(k, cfg) for k in ("S1", "S2", "S3", "S4", "S5")] == ["system"] + ["average"] * 4
    cfg["processing"]["order"] = ["repair", "hp_notch", "reref", "asr"]
    assert [ref.snapshot_reference(k, cfg) for k in ("S2", "S3", "S4", "S5", "S6")] == ["system", "system", "average", "average", "average"]


# ------------------------------------------------------------------------------------------------ panes with different rows
def test_a_split_view_shows_electrodes_on_one_side_and_pairs_on_the_other():
    m, x, _, pair_names = make_vm()
    m.set_step(0, "S0")
    m.set_step(1, "S5")
    pk = m.render(300, 400)
    assert pk.panes[0].rows == CH and pk.panes[1].rows == pair_names and len(pk.panes[1].rows) == 18
    assert pk.panes[0].layers and pk.panes[1].layers and not pk.panes[1].notice
    assert len(pk.panes[0].centres) == 19 and len(pk.panes[1].centres) == 18 and len(pk.panes[1].px_per_uv) == 18
    assert all(np.isfinite(v) and v > 0 for v in pk.panes[1].px_per_uv)
    assert m.display_rows(0) == CH and m.display_rows(1) == pair_names


def test_the_plotted_pairs_are_the_stored_pairs():
    m, x, _, pair_names = make_vm()
    m.set_step(1, "S5")
    m._ctx_pane = 1
    names, matrix = m._rows()
    got = m._samples_for(m.pane_source(1), 30.0, 32.0, matrix)
    m._ctx_pane = None
    want = pairs_of(x)[1][:, int(30 * FS):int(32 * FS)]
    assert names == pair_names and matrix is None and np.allclose(got, want)


def test_the_pairs_of_an_average_referenced_signal_equal_the_pairs_of_the_system_referenced_one():
    m, x, avg, _ = make_vm()
    m.set_step(0, "S0")
    m.set_step(1, "S4")
    m.set_pane_montage(0, "bipolar")
    m.set_pane_montage(1, "bipolar")  # allowed for an average-referenced stage: the common reference cancels
    out = []
    for p in (0, 1):
        m._ctx_pane = p
        names, matrix = m._rows()
        out.append((names, m._samples_for(m.pane_source(p), 30.0, 32.0, matrix)))
    m._ctx_pane = None
    assert out[0][0] == out[1][0] == DOUBLE_BANANA[:0] + montage_matrix("bipolar", CH)[0]
    assert np.allclose(out[0][1], out[1][1], atol=1e-3)


def test_montages_that_make_no_sense_are_refused_with_the_reason():
    m, *_ = make_vm()
    m.set_step(1, "S5")
    assert m.available_montages(1) == ("as_recorded", "ica", "ica_clean") and m.available_montages(0)[1:3] == ("average", "bipolar")
    for kind in ("average", "bipolar"):
        with pytest.raises(ValueError, match="电极对"):
            m.set_pane_montage(1, kind)
    m.set_pane_montage(0, "average")  # the electrode pane is free to choose
    m.set_step(1, "S4")
    with pytest.raises(ValueError, match="平均参考"):
        m.set_pane_montage(1, "average")
    m.set_pane_montage(1, "bipolar")


def test_another_stage_in_a_pane_drops_a_montage_that_no_longer_makes_sense():
    m, *_ = make_vm()
    m.set_step(1, "S0")
    m.set_pane_montage(1, "average")
    m.set_pane_montage(0, "average")
    said = m.set_step(1, "S5")  # the right pane now shows pairs: its average montage goes, the left pane keeps its own
    assert "右窗" in said and "电极对" in said and "左窗" not in said
    assert m.pane_montage == ["average", "as_recorded"] and m.effective_montage(1) == "as_recorded"
    assert m.set_step(1, "S0") == ""
    m.pane_montage[1] = "average"  # (a state carried over from elsewhere) is not trusted: the rows are as they are
    m.set_step(1, "S5")
    assert m.render(300, 400).panes[1].rows == pairs_of(signal())[0]


def test_overlay_and_difference_of_electrodes_with_pairs_are_refused_not_drawn_wrongly():
    m, *_ = make_vm()
    m.set_step(0, "S0")
    m.set_step(1, "S5")
    m.mode = "overlay"
    pk = m.render(300, 400)
    assert len(pk.panes) == 1 and "通道不同" in pk.panes[0].notice and not pk.panes[0].layers
    m.mode = "diff"  # the left pane shows A itself, the right pane is A - B
    pk = m.render(300, 400)
    assert pk.panes[0].layers and not pk.panes[0].notice and "通道不同" in pk.panes[1].notice and not pk.panes[1].layers
    m.set_step(1, "S4")  # electrodes with electrodes: fine
    m.mode = "overlay"
    assert len(m.render(300, 400).panes[0].layers) == 2


def test_the_status_line_names_each_pane_and_its_reference():
    m, *_ = make_vm()
    m.set_step(0, "S0")
    m.set_step(1, "S5")
    status = m.render(300, 400).status
    assert "右窗 信号已是双极" in status and "左窗" not in status.replace("左窗 导联", "")
    m.set_pane_montage(0, "average")
    assert "左窗 导联:average" in m.render(300, 400).status


def test_ica_of_the_electrodes_cannot_be_laid_on_pairs():
    from eegstudio.viewer_core.ica import fit_ica
    m, x, *_ = make_vm()
    m.set_ica(fit_ica(x[:, int(10 * FS):int(40 * FS)].astype("float64"), FS, list(CH), span=(10.0, 40.0)))
    m.set_step(1, "S5")
    m.set_pane_montage(0, "ica")
    with pytest.raises(ValueError, match="另一组通道"):
        m.set_pane_montage(1, "ica")
    pk = m.render(300, 400)
    assert pk.panes[0].rows[0].startswith("IC") or pk.panes[0].rows != CH  # the electrode pane shows the components
    assert pk.panes[1].rows == pairs_of(x)[0]


# ------------------------------------------------------------------------------------------------ analysis
def test_analysis_of_a_pair_stage_uses_its_own_rows_and_the_sides_never_mix_rows():
    m, x, _, pair_names = make_vm()
    m.set_step(0, "S0")
    m.set_step(1, "S5")
    az = Analyzer(m)
    assert not az.can_compare() and az.keys() == ["S0"]
    az.compare = True
    assert az.keys() == ["S0"]  # electrodes with pairs: no common rows, so no side by side
    res = az.run(20.0, 40.0)
    assert len(res.sides) == 1 and len(res.sides[0].rows) == 19
    m.set_active_pane(1)
    assert az.keys() == ["S5"] and az.rows()[0] == pair_names
    res = az.run(20.0, 40.0)
    assert len(res.sides) == 1 and len(res.sides[0].rows) == 18
    one = az.run(20.0, 40.0, channel=pair_names[1])
    assert one.sides[0].mean_psd.shape == res.sides[0].mean_psd.shape
    m.set_step(1, "S4")  # electrodes with electrodes
    assert az.can_compare() and az.keys() == ["S0", "S4"]


# ------------------------------------------------------------------------------------------------ records on the timeline
def test_a_timeline_source_of_pairs_takes_the_pairs_every_record_has_and_drops_stale_rows():
    t = Timeline.build([("A", "2025-12-01T10:00:00", 60.0), ("B", "2025-12-01T10:01:00", 60.0), ("C", "2025-12-01T10:02:00", 60.0)])
    x = signal()
    names, p = pairs_of(x)
    keep = [i for i, n in enumerate(names) if n != "Fz-Cz"]  # record B has no Fz-Cz
    a = ArraySource("S5", "双极", names, FS, p, reference="bipolar")
    b = ArraySource("S5", "双极", [names[i] for i in keep], FS, p[keep], reference="bipolar")
    old = ArraySource("S5", "平均", CH, FS, x, reference="average")  # an old result of another run
    src = TimelineSource("S5", "双极", CH, t, [(t.segments[0], a), (t.segments[1], b), (t.segments[2], old)])
    assert src.reference == "bipolar" and src.names == [names[i] for i in keep] and "Fz-Cz" not in src.names
    w = src.window(0.0, 180.0)
    assert w.shape == (17, 180 * int(FS)) and np.isfinite(w[:, : 120 * int(FS)]).all() and np.isnan(w[:, 120 * int(FS):]).all()  # the stale record shows nothing
    m = ViewModel({"S0": ArraySource("S0", "原始", CH, FS, np.tile(x, (1, 3))), "S5": src}, CH, t.total, timeline=t)
    m.set_step(1, "S5")
    assert m.render(300, 400).panes[1].rows == src.names
    m.jump_to(t.segments[0].offset + 30.0, span=10.0)
    assert m.render(300, 400).panes[1].notice == ""  # a record that has the stage: nothing to say
    m.jump_to(t.segments[2].offset + 30.0, span=10.0)  # the stale record: the pane is empty, and says why
    pane = m.render(300, 400).panes[1]
    assert "还没有这个阶段的结果" in pane.notice and "参考" in pane.notice
    m.jump_to(t.segments[1].offset + 50.0, span=30.0)  # a view across the end of B (has it) into C (has not): the part that exists is shown, no notice
    assert m.render(300, 400).panes[1].notice == ""


def test_a_worker_thread_asking_for_rows_does_not_disturb_the_rendering_of_the_window():
    """The analysis runs on a worker thread and asks the view model for the rows of its pane while the window renders its own panes: the pane a calculation works
    for belongs to the thread (a shared one let each thread put the other's back)."""
    import threading
    m, x, _, pair_names = make_vm()
    m.set_step(0, "S0")
    m.set_step(1, "S5")
    m.set_active_pane(1)
    az = Analyzer(m)
    errors, stop = [], threading.Event()
    old_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # (threads switch about every microsecond instead of every 5 ms: the race has a chance to show)

    def worker():
        try:
            for _ in range(4000):
                if az.rows()[0] != pair_names or m.display_rows(1) != pair_names or m.display_rows(0) != CH:
                    errors.append("worker saw the wrong rows")
                    break
        except Exception as e:  # pragma: no cover - the failure being tested for
            errors.append(repr(e))
        finally:
            stop.set()

    t = threading.Thread(target=worker)
    t.start()
    renders = 0
    while not stop.is_set() and renders < 4000:
        pk = m.render(200, 300)
        renders += 1
        if pk.panes[0].rows != CH or pk.panes[1].rows != pair_names:
            errors.append(f"render {renders} got {len(pk.panes[0].rows)} | {len(pk.panes[1].rows)} rows")
            break
    t.join()
    sys.setswitchinterval(old_interval)
    assert errors == [] and renders > 0
