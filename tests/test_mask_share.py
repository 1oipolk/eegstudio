"""How much of a seizure the first quality round masked: the numbers, and their place on the judging page."""
import json

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

from eegstudio.pipeline import mask_share

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.labels.store import LabelStore  # noqa: E402
from eegstudio.ui.label_backend import LabelBackend  # noqa: E402
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402
from eegstudio.viewer_core.source import ArraySource  # noqa: E402
from eegstudio.viewer_core.viewmodel import ViewModel  # noqa: E402

CH = ["Fp1", "F3", "C3", "C4"]
LOG = [dict(text="seizure", time_seconds=100.0), dict(text="end", time_seconds=140.0)]


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


def fitted(masks, flags=()):
    return dict(names=CH, masks=list(masks), flags=list(flags))


def m(ch, a, b, reason="flat", status="invalid", lead=0.0):
    return dict(channel=ch, start=a, end=b, reason=reason, status=status, lead=lead)


def test_the_share_is_of_the_channel_time_and_each_channel_is_counted_once():
    idx = mask_share.index_of(fitted([m("Fp1", 100, 120), m("Fp1", 110, 130), m("F3", 100, 110)]))  # (the first two overlap)
    s = mask_share.stretch(idx, 100.0, 140.0)
    assert s["masked"] == pytest.approx((30 + 10) / (4 * 40))  # Fp1: 100-130, F3: 100-110
    assert s["flagged"] == 0.0 and s["wide"] == 2
    assert mask_share.stretch(idx, 0.0, 50.0)["masked"] == 0.0 and mask_share.stretch(idx, 100.0, 100.0)["masked"] == 0.0


def test_many_channels_at_once_and_warmups_and_annotation_starts():
    idx = mask_share.index_of(fitted([m("Fp1", 0, 2, "quality_warmup", "unknown"), m("Fp1", 50, 54, "flat"), m("F3", 50, 54, "saturation"), m("C3", 52, 54, "saturation"),
                                      m("C4", 30, 31, "flat", lead=1.0)]))
    s = mask_share.stretch(idx, 0.0, 60.0)
    assert s["masked"] == pytest.approx((4 + 4 + 2 + 1 + 1) / (4 * 60))  # the warm-up is not counted; the last mask reaches back one second (annotated)
    assert s["blind"] == pytest.approx(4.0 / 60.0, abs=0.001)  # at least 2 (= wide) channels at the same time: 50-52 s has two, 52-54 s has three
    two = mask_share.stretch(idx, 50.0, 54.0)
    assert two["blind"] == 1.0


def test_flagged_clipping_is_reported_apart():
    idx = mask_share.index_of(fitted([], [m("Fp1", 10, 20, "saturation", "suspect"), m("Fp1", 30, 40, "common_mode", "suspect")]))
    s = mask_share.stretch(idx, 0.0, 100.0)
    assert s["masked"] == 0.0 and s["flagged"] == pytest.approx(10 / 400)
    short, tip = mask_share.text(s)
    assert short.startswith("掩码 0 %") and "限幅标记" in short and "没有置零" in tip


def test_the_judging_page_rows_carry_the_share(tmp_path):
    x = np.zeros((4, 250 * 600), np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, 250.0, x)}, CH, 600.0)
    viewer = ViewerBackend(vm, [("S0", "原始")])
    store = LabelStore(tmp_path / "labels", 600.0, LOG, grid=0.004)
    path = tmp_path / "fitted.json"
    path.write_text(json.dumps(fitted([m("Fp1", 100, 140), m("F3", 100, 120)])), encoding="utf-8")
    lb = LabelBackend(viewer, store, "rec", "scalp", str(path), tmp_path / "det", "tester")
    onset = next(r for r in lb.doctorReferences if r["category"] == "onset")  # the onset line knows its pair: 100 s .. 140 s
    assert onset["maskText"] == f"掩码 {100 * 60 / 160:.0f} %" and "37.5 %" in onset["maskTip"] and onset["maskShare"] == pytest.approx(60 / 160)  # Fp1 40 s + F3 20 s of 4 x 40 s
    end = next(r for r in lb.doctorReferences if r["category"] == "end")
    assert end["maskText"] == ""  # (an end line has no seizure of its own)
    lb.store.add_manual(110.0, 130.0, "")
    lb._refresh()
    seg = lb.manualSegments[0]
    assert seg["kind"] == "span" and seg["maskText"] == "掩码 " + f"{100 * (20 + 10) / (4 * 20):.0f}" + " %"
    path.write_text("{ not json", encoding="utf-8")  # being written: the row simply has no number (and nothing raises)
    lb._refresh()
    assert lb.manualSegments[0]["maskText"] == "" and lb.manualSegments[0]["maskShare"] == -1.0
